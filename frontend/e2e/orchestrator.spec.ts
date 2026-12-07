import { expect, test, type Locator, type Page } from '@playwright/test';
import { createProject, dashboardApi, registerAndSignIn, uniqueEmail } from './helpers';
import { SimulatedHost } from './simulatedHost';

// v0.5 Remote Orchestrator end to end, through the real UI against scripts/local_api.py (no route
// mocking) and a SIMULATED host: scripts/simulate_host.py runs the real Orchestrator host package with the
// simulated provider in a throwaway repository, talking only to the loopback local API.
//
// The tests share one account and the one simulated host, so they run in order.
test.describe.configure({ mode: 'serial' });

const PHRASE = 'ENABLE REMOTE EXECUTION';
const REPOSITORY = 'demo-org/web';
const HOST_NAME = 'E2E simulated host';
// The simulated_slow template runs this long; the emergency stop must cancel it well before.
const SLOW_SECONDS = 150;
// Agent output that must render as text in the log viewer, never as markup.
const SCRIPT_LINE = 'Fix <script>window.__orchXss = 1</script> totals';

const host = new SimulatedHost();
const email = uniqueEmail('orchestrator');
let page: Page;
let projectId = '';
let hostId = '';
let jobId = '';
let slowJobId = '';
let taskId = '';

const xssFired = (p: Page) => p.evaluate(() => (globalThis as { __orchXss?: number }).__orchXss);

/** The value of the option whose text contains `text` (option labels include generated details). */
async function optionValue(select: Locator, text: string) {
  const option = select.locator('option', { hasText: text });
  await expect(option).toHaveCount(1);
  return (await option.getAttribute('value')) ?? '';
}

/** Repeats `check` after reloading the page until it passes (pages poll slowly without the live channel). */
async function refreshUntil(p: Page, check: () => Promise<void>, timeout = 60_000) {
  await expect(async () => {
    await p.reload();
    await check();
  }).toPass({ timeout, intervals: [1_000, 2_000, 3_000] });
}

async function confirmPhrase(dialog: Locator, confirmButton: string) {
  const confirm = dialog.getByRole('button', { name: confirmButton });
  await dialog.getByLabel(/to confirm/).fill(PHRASE.toLowerCase());
  await expect(confirm).toBeDisabled();
  await dialog.getByLabel(/to confirm/).fill('ENABLE REMOTE EXECUTIO');
  await expect(confirm).toBeDisabled();
  await dialog.getByLabel(/to confirm/).fill(PHRASE);
  await expect(confirm).toBeEnabled();
  return confirm;
}

test.beforeAll(async ({ browser }) => {
  page = await browser.newPage();
});

test.afterAll(async () => {
  await host.stop();
  await page?.close();
});

test('safety defaults: execution is off until enabled with the confirmation phrase; emergency stop', async ({
  request,
}) => {
  await registerAndSignIn(page, email);
  projectId = await createProject(page, 'Orchestrated web');
  const api = dashboardApi(request, email);

  // Infrastructure warns that remote execution is disabled, and there are no hosts yet.
  await page.goto('/infrastructure');
  await expect(page.getByTestId('remote-disabled-banner')).toContainText('Remote execution is disabled.');
  await expect(page.getByText('No hosts registered')).toBeVisible();

  // The server refuses to enable execution without the exact phrase.
  const refused = await api.send('PUT', '/v1/execution/settings', {
    remote_execution_enabled: true,
    confirm: PHRASE.toLowerCase(),
  });
  expect(refused.status).toBe(422);
  expect(refused.body.error.code).toBe('confirmation_required');

  // Account: enabling needs the phrase typed exactly.
  await page.goto('/infrastructure/settings');
  const account = page.getByRole('region', { name: 'Account execution' });
  await expect(account).toContainText('remote execution Disabled');
  await account.getByRole('button', { name: 'Enable remote execution…' }).click();
  let dialog = page.getByRole('alertdialog', { name: 'Enable remote execution?' });
  let confirm = await confirmPhrase(dialog, 'Enable remote execution');
  await confirm.click();
  await expect(dialog).toHaveCount(0);
  await expect(account).toContainText('remote execution Enabled');
  await expect(account).toContainText('automatic dispatch Disabled');
  await expect(page.getByTestId('remote-disabled-banner')).toHaveCount(0);

  // Hosts report every 15 seconds (the minimum), so the simulated host notices changes quickly.
  const thresholds = page.getByRole('region', { name: 'Approval and thresholds' });
  await thresholds.getByLabel('Heartbeat interval (seconds)').fill('15');
  await thresholds.getByRole('button', { name: 'Save settings' }).click();
  await expect(page.getByText('Settings saved.')).toBeVisible();

  // Project policy: off by default; enabling needs the phrase; repositories and providers are allow-lists.
  const policy = page.getByTestId('policy-editor');
  await expect(policy).toContainText('Execution Disabled');
  await expect(policy).toContainText('Kill switch Off');
  await policy.getByRole('button', { name: 'Enable execution…' }).click();
  dialog = page.getByRole('alertdialog', { name: 'Enable execution for this project?' });
  confirm = await confirmPhrase(dialog, 'Enable');
  await confirm.click();
  await expect(dialog).toHaveCount(0);
  await expect(policy).toContainText('Execution Enabled');
  await policy.getByLabel('Allowed repositories (owner/name, one per line)').fill(REPOSITORY);
  await policy.getByRole('checkbox', { name: 'Simulated (testing only)' }).check();
  await policy.getByRole('button', { name: 'Save policy' }).click();
  await expect(policy.getByText('Policy saved.')).toBeVisible();
  const saved = await api.get(`/v1/projects/${projectId}/execution-policy`);
  expect(saved.body.data).toMatchObject({
    execution_enabled: true,
    allowed_repositories: [REPOSITORY],
    allowed_providers: ['simulated'],
  });

  // Emergency stop: needs a reason.
  const estop = page.getByRole('region', { name: 'Emergency stop' });
  await estop.getByRole('button', { name: 'Emergency stop', exact: true }).click();
  dialog = page.getByRole('alertdialog', { name: 'Activate the emergency stop?' });
  await expect(dialog.getByRole('button', { name: 'Stop all execution' })).toBeDisabled();
  await dialog.getByLabel('Reason (recorded in the audit log)').fill('E2E drill <b>not bold</b>');
  await dialog.getByRole('button', { name: 'Stop all execution' }).click();
  await expect(page.getByTestId('emergency-stop-banner')).toContainText('Emergency stop is active.');
  await expect(page.getByTestId('emergency-stop-banner')).toContainText('Reason: E2E drill <b>not bold</b>');
  await expect(page.locator('b', { hasText: 'not bold' })).toHaveCount(0);

  // Clearing it needs a reason AND the phrase (the server refuses it without).
  const clearRefused = await api.send('POST', '/v1/execution/emergency-stop/clear', { reason: 'no phrase' });
  expect(clearRefused.status).toBe(422);
  await estop.getByRole('button', { name: 'Clear emergency stop…' }).click();
  dialog = page.getByRole('alertdialog', { name: 'Clear the emergency stop?' });
  const clear = dialog.getByRole('button', { name: 'Clear emergency stop' });
  await dialog.getByLabel(/to confirm/).fill(PHRASE);
  await expect(clear).toBeDisabled(); // no reason yet
  await dialog.getByLabel('Reason (recorded in the audit log)').fill('Drill finished');
  await dialog.getByLabel(/to confirm/).fill('ENABLE');
  await expect(clear).toBeDisabled(); // wrong phrase
  await dialog.getByLabel(/to confirm/).fill(PHRASE);
  await clear.click();
  await expect(page.getByTestId('emergency-stop-banner')).toHaveCount(0);
  await expect(estop.getByRole('button', { name: 'Emergency stop', exact: true })).toBeVisible();
});

test('enrollment: a one-time token registers the simulated host, which comes online and is enabled', async ({
  request,
}) => {
  test.setTimeout(150_000);
  await page.goto('/infrastructure/enroll');
  await page.getByLabel('Name (optional)').fill('E2E workstation');
  await page.getByRole('button', { name: 'Create enrollment token' }).click();
  const created = page.getByTestId('created-token');
  await expect(created).toContainText('it is shown only once');
  const token = ((await page.getByTestId('token-value').textContent()) ?? '').trim();
  expect(token).toMatch(/^pmle_/);
  await expect(page.getByTestId('token-row').filter({ hasText: 'E2E workstation' })).toHaveCount(1);

  // The token is never listed again by the API, and it is gone from the page after navigating away.
  const listed = await dashboardApi(request, email).get('/v1/hosts/enrollment-tokens');
  expect(listed.status).toBe(200);
  expect(JSON.stringify(listed.body)).not.toContain(token);
  await page.goto('/infrastructure');
  await page.goto('/infrastructure/enroll');
  await expect(page.getByTestId('token-row').filter({ hasText: 'E2E workstation' })).toHaveCount(1);
  await expect(page.getByTestId('created-token')).toHaveCount(0);
  await expect(page.getByText(token)).toHaveCount(0);

  // Register the simulated host with it.
  host.start(token, { repository: REPOSITORY, displayName: HOST_NAME, slowSeconds: SLOW_SECONDS });

  await page.goto('/infrastructure');
  const row = page.getByTestId('host-row').filter({ hasText: HOST_NAME });
  await refreshUntil(page, async () => {
    await expect(row, host.log()).toContainText('Online', { timeout: 1_000 });
  });
  await expect(row).toContainText('Disabled'); // execution stays off on a new host
  await expect(page.getByTestId('remote-disabled-banner')).toHaveCount(0);

  // Host facts reported by the Orchestrator.
  await row.getByRole('link', { name: HOST_NAME }).click();
  await expect(page).toHaveURL(/\/infrastructure\/hosts\/hst_[0-9a-z]{26}$/);
  hostId = page.url().split('/').pop()!;
  await expect(page.getByRole('heading', { level: 1 })).toContainText(HOST_NAME);
  await expect(page.getByRole('heading', { level: 1 })).toContainText('Online');
  const card = (name: string) =>
    page.locator('section', { has: page.getByRole('heading', { name, exact: true }) });
  const facts = card('Host');
  await expect(facts).toContainText(hostId);
  await expect(facts).toContainText('Operation modeManaged');
  await expect(facts).toContainText('simulated'); // tags
  await expect(facts.getByText('Compatible', { exact: true })).toBeVisible();
  await expect(card('Providers').locator('li', { hasText: 'Simulated (testing only)' })).toContainText(
    'Available',
  );
  const capacity = card('Capacity');
  await expect(capacity).toContainText('Execution (dashboard)Disabled');
  await expect(capacity).toContainText('Execution (local config)Enabled');

  // Enable execution on the host: phrase required.
  await page.getByRole('tab', { name: 'Configuration' }).click();
  await page.getByRole('button', { name: 'Enable execution on this host…' }).click();
  const dialog = page.getByRole('alertdialog', { name: 'Enable remote execution on this host?' });
  const confirm = await confirmPhrase(dialog, 'Enable execution');
  await confirm.click();
  await expect(page.getByRole('button', { name: 'Disable execution on this host' })).toBeVisible();
  await page.goto('/infrastructure');
  await expect(row).toContainText('Enabled');
});

test('job lifecycle: profiles, draft from a task, approval, dispatch, simulated run, log and results', async () => {
  test.setTimeout(180_000);

  // Execution profile (simulated provider, fixed command template) through the UI.
  await page.goto('/agents/execution-profiles');
  await page.getByRole('button', { name: 'New execution profile' }).click();
  const execForm = page.getByTestId('execution-profile-form');
  await execForm.getByLabel('Name', { exact: true }).fill('Simulated success');
  await execForm
    .getByLabel('Runtime (coding agent)', { exact: true })
    .selectOption({ label: 'Simulated (testing only)' });
  await execForm
    .getByLabel('Command template', { exact: true })
    .selectOption({ label: 'Simulated — success' });
  await execForm.getByRole('button', { name: 'Create execution profile' }).click();
  await expect(page).toHaveURL(/\/agents\/execution-profiles\/exp_[0-9a-z]+/);

  // Agent profile using it, limited to the repository.
  await page.goto('/agents/profiles');
  await page.getByRole('button', { name: 'New agent profile' }).click();
  const agentForm = page.getByTestId('agent-profile-form');
  await agentForm.getByLabel('Name', { exact: true }).fill('Simulated developer');
  await agentForm
    .getByLabel('Runtime (coding agent)', { exact: true })
    .selectOption({ label: 'Simulated (testing only)' });
  const execSelect = agentForm.getByLabel('Execution profile', { exact: true });
  await execSelect.selectOption(await optionValue(execSelect, 'Simulated success'));
  await agentForm.getByLabel('Repositories (owner/name, one per line)').fill(REPOSITORY);
  await agentForm.getByRole('button', { name: 'Create agent profile' }).click();
  await expect(page).toHaveURL(/\/agents\/profiles\/agp_[0-9a-z]+/);

  // A task.
  await page.goto(`/tasks/new?project=${projectId}`);
  const taskForm = page.getByRole('form', { name: 'Task' });
  await taskForm.getByLabel('Title').fill('Checkout totals');
  await taskForm.getByLabel('Acceptance criteria').fill('Totals include tax');
  await taskForm.getByRole('button', { name: 'Create task' }).click();
  await expect(page).toHaveURL(/\/tasks\/tsk_[^/?]+\?project=/);
  taskId = new URL(page.url()).pathname.split('/').pop()!;
  await expect(page.getByRole('region', { name: 'Task summary' })).toContainText('Backlog');

  // New job from the task: render a prompt from a built-in template, edit it, save a draft, submit.
  await page.goto(`/orchestrator/jobs/new?project=${projectId}&task=${taskId}`);
  const form = page.getByRole('form', { name: 'New job' });
  await expect(form.getByLabel('Task')).toHaveValue(taskId);
  const profileSelect = form.getByLabel('Agent profile');
  await profileSelect.selectOption(await optionValue(profileSelect, 'Simulated developer'));
  const templateSelect = form.getByLabel('Prompt template');
  await templateSelect.selectOption(await optionValue(templateSelect, 'Feature implementation'));
  await expect(templateSelect.locator('option', { hasText: '(built-in) (built-in)' })).toHaveCount(0);
  await form.getByRole('button', { name: 'Render prompt' }).click();
  const promptBox = form.getByLabel('Prompt (plain text, sent exactly as written)');
  await expect(promptBox).toHaveValue(/Checkout totals/);
  await expect(promptBox).toHaveValue(/BEGIN UNTRUSTED DATA/);
  const rendered = await promptBox.inputValue();
  await promptBox.fill(`${SCRIPT_LINE}\n\n${rendered}`);
  await form.getByRole('button', { name: 'Create draft' }).click();
  await expect(page.getByTestId('draft-created')).toContainText('Draft saved.');
  await page.getByRole('button', { name: 'Submit for approval' }).click();
  await expect(page).toHaveURL(/\/orchestrator\/jobs\/job_[0-9a-z]+$/);
  jobId = page.url().split('/').pop()!;

  const title = page.getByRole('heading', { level: 1 });
  const actions = page.getByRole('region', { name: 'Job actions' });
  await expect(title).toContainText('Awaiting approval');
  await expect(page.getByTestId('prompt-text')).toContainText(SCRIPT_LINE);

  // Approve: the dialog shows the prompt hash being approved.
  const hash = ((await page.getByTestId('prompt-hash').textContent()) ?? '').trim();
  await actions.getByRole('button', { name: 'Approve' }).click();
  let dialog = page.getByRole('dialog', { name: 'Approve job' });
  await expect(dialog).toContainText(hash);
  await dialog.getByRole('button', { name: 'Approve' }).click();
  await expect(actions).toContainText('Job approved.');
  await expect(title).toContainText('Queued');

  // Dispatch: the preview lists the simulated host as eligible.
  await actions.getByRole('button', { name: 'Dispatch' }).click();
  dialog = page.getByRole('dialog', { name: 'Dispatch job' });
  const candidate = dialog.getByTestId('dispatch-candidate').filter({ hasText: HOST_NAME });
  await expect(candidate).toContainText('Eligible');
  await expect(candidate.getByRole('radio')).toBeEnabled();
  await candidate.getByRole('radio').check();
  await dialog.getByRole('button', { name: 'Dispatch' }).click();
  await expect(actions).toContainText('Job dispatched.');

  // The host claims and runs it; the page follows the job to completion.
  await expect(title, host.log()).toContainText('Completed', { timeout: 90_000 });
  const result = page.getByTestId('agent-result');
  await expect(result).toContainText('Simulated job completed');
  await expect(result).toContainText(`${REPOSITORY}@`);
  await expect(page.getByTestId('history-entry').filter({ hasText: '→ Running' })).toHaveCount(1);
  await expect(page.getByTestId('history-entry').filter({ hasText: '→ Completed' })).toHaveCount(1);

  // The log: agent output, including the request line with <script>, rendered as plain text.
  const log = page.getByRole('list', { name: 'Log events' });
  await expect(page.getByTestId('log-state')).toHaveText('Log complete');
  await expect(log.getByTestId('log-line').filter({ hasText: 'agent started (simulated)' })).toHaveCount(1);
  await expect(log.getByTestId('log-line').filter({ hasText: `request: ${SCRIPT_LINE}` })).toHaveCount(1);
  await expect(log.getByTestId('log-line').filter({ hasText: 'job finished: completed' })).toHaveCount(1);
  await expect(page.locator('script', { hasText: '__orchXss' })).toHaveCount(0);
  expect(await xssFired(page)).toBeUndefined();

  // A finished job never changes its task's status; the reported commit is linked on the task.
  const linked = page.getByRole('region', { name: 'Linked task' });
  await expect(linked).toContainText('Task status: Backlog');
  await linked.getByRole('link', { name: /Checkout totals/ }).click();
  await expect(page).toHaveURL(new RegExp(`/tasks/${taskId}`));
  await expect(page.getByRole('region', { name: 'Task summary' })).toContainText('Backlog');
  await expect(page.getByTestId('github-linked')).toContainText(`in ${REPOSITORY}`);
  expect(await xssFired(page)).toBeUndefined();
});

test('emergency stop cancels a running job; clearing needs the phrase', async ({ request }) => {
  test.setTimeout(180_000);
  const api = dashboardApi(request, email);
  // A slow simulated job, set up through the API (the UI flow is covered above).
  const exec = await api.post('/v1/execution-profiles', {
    name: 'Simulated slow',
    provider: 'simulated',
    command_template: 'simulated_slow',
    parameters: {},
    env_allowlist: [],
    max_duration_seconds: 600,
    max_output_bytes: 1_000_000,
  });
  const agent = await api.post('/v1/agent-profiles', {
    name: 'Slow simulated developer',
    role: 'software_developer',
    provider: 'simulated',
    execution_profile_id: exec.execution_profile_id,
    repositories: [REPOSITORY],
  });
  const task = await api.post(`/v1/projects/${projectId}/tasks`, { title: 'Long running refactor' });
  let job = await api.post(`/v1/projects/${projectId}/tasks/${task.task_id}/jobs`, {
    agent_profile_id: agent.agent_profile_id,
    prompt: 'Refactor the checkout module slowly.',
  });
  job = await api.post(`/v1/jobs/${job.job_id}/submit`, {});
  job = await api.post(`/v1/jobs/${job.job_id}/approve`, { prompt_hash: job.prompt_hash });
  job = await api.post(`/v1/jobs/${job.job_id}/dispatch`, {});
  slowJobId = job.job_id;

  // The job page follows it to Running and the log grows while it runs.
  await page.goto(`/orchestrator/jobs/${slowJobId}`);
  const title = page.getByRole('heading', { level: 1 });
  await expect(title, host.log()).toContainText('Running', { timeout: 90_000 });
  await expect(page.getByTestId('log-state')).toHaveText('Live — updating');
  const lines = page.getByRole('list', { name: 'Log events' }).getByTestId('log-line');
  await expect(lines.filter({ hasText: 'working... step' }).first()).toBeVisible({ timeout: 30_000 });
  const seen = await lines.count();
  await expect.poll(() => lines.count(), { timeout: 30_000 }).toBeGreaterThan(seen);

  // Emergency stop from the settings page.
  await page.goto('/infrastructure/settings');
  const estop = page.getByRole('region', { name: 'Emergency stop' });
  await estop.getByRole('button', { name: 'Emergency stop', exact: true }).click();
  let dialog = page.getByRole('alertdialog', { name: 'Activate the emergency stop?' });
  await dialog.getByLabel('Reason (recorded in the audit log)').fill('Runaway job in E2E');
  await dialog.getByRole('button', { name: 'Stop all execution' }).click();
  await expect(page.getByTestId('emergency-stop-banner')).toContainText('Reason: Runaway job in E2E');

  // The host learns it on its next heartbeat and stops the agent: the job ends cancelled.
  await page.goto(`/orchestrator/jobs/${slowJobId}`);
  await expect(page.getByTestId('execution-banners')).toContainText('Emergency stop is active.');
  await expect(title, host.log()).toContainText('Cancelled', { timeout: 90_000 });
  await expect(page.getByTestId('log-state')).toHaveText('Log complete', { timeout: 30_000 });
  await expect(lines.filter({ hasText: 'job finished: cancelled' })).toHaveCount(1);
  expect((await api.get(`/v1/projects/${projectId}/tasks/${task.task_id}`)).body.data.status).toBe('backlog');

  // Clearing: a reason and the exact phrase.
  await page.goto('/infrastructure/settings');
  await estop.getByRole('button', { name: 'Clear emergency stop…' }).click();
  dialog = page.getByRole('alertdialog', { name: 'Clear the emergency stop?' });
  await dialog.getByLabel('Reason (recorded in the audit log)').fill('Job reviewed');
  const clear = await confirmPhrase(dialog, 'Clear emergency stop');
  await clear.click();
  await expect(page.getByTestId('emergency-stop-banner')).toHaveCount(0);
});

test('rules: a recommend-mode rule from the catalogue recommends a transition the user applies', async ({
  request,
}) => {
  const api = dashboardApi(request, email);
  const task = await api.post(`/v1/projects/${projectId}/tasks`, {
    title: 'Payment retries',
    acceptance_criteria: [{ text: 'Retries three times' }],
  });

  await page.goto('/orchestrator/rules');
  await page.getByRole('button', { name: 'New rule' }).click();
  const form = page.getByRole('form', { name: 'New rule' });
  await form.getByLabel('Name').fill('Start QA when ready');
  await form.getByLabel('Scope').selectOption(projectId);
  await form.getByLabel('When (trigger)').selectOption({ label: 'A task becomes ready for QA' });
  await form.getByLabel('Then (action)').selectOption({ label: 'Recommend a task status change' });
  await form.getByLabel('To status').selectOption('qa_in_progress');
  await expect(form.getByRole('radio', { name: /^Recommend/ })).toBeChecked();
  await form.getByRole('button', { name: 'Create rule' }).click();
  await expect(page).toHaveURL(/\/orchestrator\/rules\/rul_[0-9a-z]+$/);
  await expect(page.getByRole('heading', { level: 1 })).toContainText('Start QA when ready');

  // Trigger it: the task reaches Ready for QA.
  for (const to of ['ready_for_development', 'in_development', 'ready_for_qa']) {
    await api.post(`/v1/projects/${projectId}/tasks/${task.task_id}/transition`, { to });
  }

  // The recommendation appears; nothing changed yet.
  await page.goto('/orchestrator/recommendations');
  const rec = page.getByTestId('recommendation').filter({ hasText: 'rule “Start QA when ready”' });
  await expect(async () => {
    await page.reload();
    await expect(rec).toHaveCount(1, { timeout: 2_000 });
  }).toPass({ timeout: 30_000 });
  expect((await api.get(`/v1/projects/${projectId}/tasks/${task.task_id}`)).body.data.status).toBe(
    'ready_for_qa',
  );

  // Apply it as the user.
  await rec.getByRole('button', { name: /^Apply:/ }).click();
  const dialog = page.getByRole('dialog', { name: 'Apply recommendation' });
  await dialog.getByRole('button', { name: 'Apply' }).click();
  await expect(page.getByText('1 applied, 0 dismissed.')).toBeVisible();
  await expect(rec).toHaveCount(0);

  await page.goto(`/tasks/${task.task_id}?project=${projectId}`);
  await expect(page.getByRole('region', { name: 'Task summary' })).toContainText('QA in progress');
  await expect(page.getByRole('region', { name: 'History' })).toContainText(
    'Changed status from Ready for QA to QA in progress',
  );
});

test('tenant isolation: another account cannot see the hosts or jobs', async ({ browser, request }) => {
  expect(hostId && jobId && slowJobId).toBeTruthy();
  const otherEmail = uniqueEmail('orchestrator-other');
  const context = await browser.newContext();
  const other = await context.newPage();
  try {
    await registerAndSignIn(other, otherEmail);
    await other.goto('/infrastructure');
    await expect(other.getByText('No hosts registered')).toBeVisible();
    await expect(other.getByTestId('host-row')).toHaveCount(0);
    await expect(other.getByTestId('remote-disabled-banner')).toBeVisible();

    await other.goto(`/infrastructure/hosts/${hostId}`);
    await expect(other.getByText('Host not found', { exact: true })).toBeVisible();
    await other.goto(`/orchestrator/jobs/${jobId}`);
    await expect(other.getByText('Job not found', { exact: true })).toBeVisible();
    await expect(other.getByTestId('prompt-text')).toHaveCount(0);

    const api = dashboardApi(request, otherEmail);
    for (const path of [
      `/v1/hosts/${hostId}`,
      `/v1/hosts/${hostId}/worktrees`,
      `/v1/jobs/${jobId}`,
      `/v1/jobs/${jobId}/events`,
      `/v1/jobs/${jobId}/history`,
      `/v1/jobs/${jobId}/dispatch-preview`,
      `/v1/jobs/${slowJobId}`,
    ]) {
      expect((await api.get(path)).status, path).toBe(404);
    }
    for (const path of [
      `/v1/jobs/${jobId}/cancel`,
      `/v1/jobs/${jobId}/retry`,
      `/v1/jobs/${slowJobId}/dispatch`,
    ]) {
      expect((await api.send('POST', path, {})).status, path).toBe(404);
    }
    expect((await api.send('PATCH', `/v1/hosts/${hostId}`, { enabled: false })).status).toBe(404);
    const hosts = await api.get('/v1/hosts');
    expect(hosts.status).toBe(200);
    expect(JSON.stringify(hosts.body)).not.toContain(hostId);
    const jobs = await api.get('/v1/jobs');
    expect(jobs.status).toBe(200);
    expect(JSON.stringify(jobs.body)).not.toContain(jobId);
  } finally {
    await context.close();
  }
});
