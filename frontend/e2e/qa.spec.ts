import { expect, test, type Page } from '@playwright/test';
import { API, createApiKey, registerAndSignIn, uniqueEmail } from './helpers';

// v0.3 QA Manager end to end, as the account owner, through the real UI against scripts/local_api.py:
// test case → plan → run with a failure → defect → fix workflow → retest → verified, an automated
// report sent with an API key, and a release readiness assessment over the exact release commit.
// No real GitHub or AWS is contacted.

const REPO = 'acme/web';
const FAILING_SHA = '1111111aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa';
const FIX_SHA = '2222222bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb';
// Submitted text that must render as text, never as markup.
const CASE_TITLE = 'Checkout <script>window.__qaXss = 1</script> applies discount';
const XSS_MESSAGE = '<img src=x onerror="window.__qaXss = 2"> expected 302, got 500';

/** Starts a run of the plan from the Runs page form and returns its id. */
async function startRun(page: Page, projectId: string, planId: string, name: string, sha: string) {
  await page.goto(`/qa/runs?project=${projectId}&new=1&plan_id=${planId}`);
  const form = page.getByRole('region', { name: 'New run' });
  await expect(form.getByLabel('Test plan')).toHaveValue(planId);
  await form.getByLabel('Environment', { exact: true }).selectOption('staging');
  await form.getByLabel('Run name (optional)').fill(name);
  await form.getByLabel('Repository').fill(REPO);
  await form.getByLabel('Branch').fill('main');
  await form.getByLabel('Commit SHA').fill(sha);
  await form.getByRole('button', { name: 'Start run' }).click();
  await expect(page).toHaveURL(/\/qa\/runs\/[^/?]+\?project=/);
  await expect(page.getByRole('heading', { level: 2, name })).toBeVisible();
  return new URL(page.url()).pathname.split('/').pop()!;
}

/** Opens the single (not yet started) case of the current run in the executor. */
async function openExecution(page: Page) {
  const row = page.getByTestId('execution-row');
  await expect(row).toHaveCount(1);
  await expect(row).toContainText(CASE_TITLE);
  await row.getByRole('link', { name: `Execute ${CASE_TITLE}` }).click();
  await expect(page.getByRole('heading', { level: 2, name: CASE_TITLE })).toBeVisible();
}

async function changeDefectStatus(page: Page, label: string) {
  const status = page.getByRole('region', { name: 'Status' });
  await status.getByLabel('New status').selectOption({ label });
  await status.getByRole('button', { name: 'Change status' }).click();
  await expect(page.getByRole('region', { name: 'Status' })).toContainText(`Current status: ${label}.`);
}

test('QA Manager owner workflow: case, plan, run, defect, retest, automated report, readiness', async ({
  page,
  request,
}) => {
  page.on('dialog', (dialog) => void dialog.accept());
  await registerAndSignIn(page, uniqueEmail('qa'));
  const nav = page.getByRole('navigation', { name: 'Dashboard' });
  const key = await createApiKey(page, 'CI reporter');

  // A project to hold the QA data.
  await nav.getByRole('link', { name: 'Projects', exact: true }).click();
  await page.getByRole('button', { name: 'New project' }).click();
  await page.getByLabel('Project name').fill('Storefront');
  await page.getByRole('button', { name: 'Create project' }).click();
  await expect(page).toHaveURL(/\/projects\/prj_[0-9a-z]{26}$/);
  const projectId = page.url().split('/projects/')[1];

  // QA section: the project is selected through ?project= and shown in the picker.
  await expect(nav.getByRole('link', { name: 'QA', exact: true })).toBeVisible();
  await page.goto(`/qa?project=${projectId}`);
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  await expect(page.getByLabel('Project', { exact: true })).toHaveValue(projectId);
  const qaNav = page.getByRole('navigation', { name: 'QA sections' });

  // Test case with two steps. The <script> in the title is stored and shown as text.
  await qaNav.getByRole('link', { name: 'Test Cases' }).click();
  await expect(page).toHaveURL(new RegExp(`/qa/cases\\?project=${projectId}`));
  await page.getByRole('button', { name: 'New test case' }).click();
  const caseForm = page.getByRole('form', { name: 'Create test case' });
  await caseForm.getByLabel('Title').fill(CASE_TITLE);
  await caseForm.getByLabel('Feature').fill('Checkout');
  await caseForm.getByLabel('Step 1 instruction').fill('Add an item and apply code SAVE10');
  await caseForm.getByLabel('Step 1 expected result').fill('The code is accepted');
  await caseForm.getByRole('button', { name: 'Add step' }).click();
  await caseForm.getByLabel('Step 2 instruction').fill('Open the order summary');
  await caseForm.getByLabel('Step 2 expected result').fill('Total shows a 10% discount');
  await caseForm.getByRole('button', { name: 'Create test case' }).click();
  await expect(page).toHaveURL(/\/qa\/cases\/[^/?]+\?project=/);
  await expect(page.getByRole('heading', { level: 1, name: CASE_TITLE })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Current version (v1)' })).toBeVisible();
  await expect(page.getByText('Open the order summary')).toBeVisible();
  await expect(page.locator('script', { hasText: '__qaXss' })).toHaveCount(0);
  expect(await page.evaluate(() => (globalThis as { __qaXss?: number }).__qaXss)).toBeUndefined();

  // Test plan containing the case.
  await qaNav.getByRole('link', { name: 'Test Plans' }).click();
  await page.getByRole('button', { name: 'New test plan' }).click();
  const planForm = page.getByRole('form', { name: 'Create plan' });
  await planForm.getByLabel('Name', { exact: true }).fill('Checkout regression');
  await planForm.getByRole('button', { name: 'Create plan' }).click();
  await expect(page).toHaveURL(/\/qa\/plans\/[^/?]+\?project=/);
  const planId = new URL(page.url()).pathname.split('/').pop()!;
  await page.getByRole('button', { name: 'Manage cases' }).click();
  await page.getByLabel('Search test cases to add').fill('Checkout');
  await page.getByRole('button', { name: 'Search', exact: true }).click();
  await page.getByRole('button', { name: `Add ${CASE_TITLE}` }).click();
  await expect(page.getByRole('list', { name: 'Cases in plan order' })).toContainText(CASE_TITLE);
  await page.getByRole('button', { name: 'Save cases' }).click();
  await expect(page.getByRole('heading', { name: 'Test cases (1)' })).toBeVisible();
  await expect(page.getByRole('link', { name: 'Start a test run' })).toBeVisible();

  // Run 1 on the failing commit: step 1 passes, step 2 fails with an actual result.
  const firstRunId = await startRun(page, projectId, planId, 'Sprint 12 run', FAILING_SHA);
  await openExecution(page);
  await expect(page.getByTestId('case-version')).toHaveText('Executing version 1');
  await page.getByRole('group', { name: 'Result for step 1' }).getByRole('radio', { name: 'Passed' }).check();
  await page.getByRole('group', { name: 'Result for step 2' }).getByRole('radio', { name: 'Failed' }).check();
  await page.getByLabel('Actual result for step 2').fill('Total shows the full price');
  await page.getByRole('button', { name: 'Finalize…' }).click();
  await page.getByRole('button', { name: 'Finalize as Failed' }).click();
  await expect(page.getByTestId('overall-result')).toHaveText('Failed');

  // Defect from the failed execution: run, commit and actual result are copied over.
  await page.getByRole('button', { name: 'Create defect' }).click();
  await expect(page.getByLabel('Defect title')).toHaveValue(`Failed: ${CASE_TITLE}`);
  await expect(page.getByLabel('Severity')).toHaveValue('high');
  await page.getByRole('button', { name: 'Create defect' }).click();
  await expect(page).toHaveURL(/\/qa\/defects\/[^/?]+\?project=/);
  const defectId = new URL(page.url()).pathname.split('/').pop()!;
  const summary = page.getByRole('region', { name: `Failed: ${CASE_TITLE}` });
  await expect(summary.getByRole('heading', { level: 2 })).toHaveText(`Failed: ${CASE_TITLE}`);
  await expect(summary).toContainText('Step 2: Total shows the full price');
  await expect(summary).toContainText(REPO);
  await expect(summary.getByRole('link', { name: /Run execution/ })).toBeVisible();
  await expect(page.getByRole('region', { name: 'Status' })).toContainText('Current status: Open.');

  // Fix workflow up to ready for retest.
  for (const status of ['Triaged', 'Assigned', 'In development', 'Ready for retest']) {
    await changeDefectStatus(page, status);
  }
  await expect(page.getByRole('list', { name: 'Defect history' })).toContainText(
    'In development → Ready for retest',
  );

  // The first run is completed (its failure stays recorded).
  await page.goto(`/qa/runs/${firstRunId}?project=${projectId}`);
  await page.getByRole('button', { name: 'Complete run' }).click();
  await expect(page.getByText('Run completed.')).toBeVisible();

  // Run 2 (retest) on the fix commit: everything passes, then the run is completed.
  const retestRunId = await startRun(page, projectId, planId, 'Retest run', FIX_SHA);
  await openExecution(page);
  for (const step of [1, 2]) {
    await page
      .getByRole('group', { name: `Result for step ${step}` })
      .getByRole('radio', { name: 'Passed' })
      .check();
  }
  await page.getByRole('button', { name: 'Finalize…' }).click();
  await page.getByRole('button', { name: 'Finalize as Passed' }).click();
  await expect(page.getByTestId('overall-result')).toHaveText('Passed');
  await expect(page.getByRole('button', { name: 'Create defect' })).toHaveCount(0);
  await page.getByRole('link', { name: '← Back to run' }).click();
  await expect(page.getByTestId('execution-row')).toContainText('Passed');
  await page.getByRole('button', { name: 'Complete run' }).click();
  await expect(page.getByText('Run completed.')).toBeVisible();

  // Record the retest on the defect, then verify it.
  await page.goto(`/qa/defects/${defectId}?project=${projectId}`);
  const retest = page.getByRole('region', { name: 'Retest' });
  await retest.getByRole('button', { name: 'Record retest' }).click();
  const runSelect = retest.getByLabel('Retest run');
  const runOption = runSelect.locator(`option[value="${retestRunId}"]`);
  await expect(runOption).toHaveText(/^Retest run · /);
  await runSelect.selectOption(retestRunId);
  const caseSelect = retest.getByLabel('Retest case');
  await expect(caseSelect.locator('option', { hasText: `${CASE_TITLE} (passed)` })).toHaveCount(1);
  await expect(caseSelect).not.toHaveValue('');
  await retest.getByLabel('Retest note').fill('Discount applied on the fix commit');
  await retest.getByRole('button', { name: 'Save retest' }).click();
  await expect(retest.getByText('Retest recorded.', { exact: false })).toBeVisible();
  await expect(retest).toContainText('Last retest: Passed');
  await changeDefectStatus(page, 'Retesting');
  await changeDefectStatus(page, 'Verified');
  await expect(page.getByRole('list', { name: 'Defect history' })).toContainText('Retesting → Verified');

  // An automated report sent by CI with the API key, for the fix commit, plus a failing
  // report for another commit whose message carries markup.
  const post = (body: unknown) =>
    request.post(`${API}/v1/qa/reports`, {
      headers: { 'Content-Type': 'application/json', 'X-API-Key': key },
      data: body,
    });
  const unit = await post({
    schema_version: '1',
    project_id: projectId,
    suite: 'unit',
    framework: 'pytest',
    environment: 'staging',
    repository: REPO,
    branch: 'main',
    commit_sha: FIX_SHA,
    workflow: { run_id: '42', conclusion: 'success' },
    results: [
      { name: 'test_discount', classname: 'tests.test_checkout', status: 'passed', duration_ms: 12 },
      { name: 'test_total', classname: 'tests.test_checkout', status: 'passed', duration_ms: 8 },
    ],
  });
  expect(unit.status()).toBe(202);
  expect(await unit.json()).toMatchObject({ success: true, status: 'queued' });
  const nightly = await post({
    project_id: projectId,
    suite: 'nightly-e2e',
    environment: 'staging',
    repository: REPO,
    branch: 'main',
    commit_sha: FAILING_SHA,
    results: [
      { name: 'checkout works', status: 'passed' },
      { name: 'discount total', status: 'failed', message: XSS_MESSAGE },
    ],
  });
  expect(nightly.status()).toBe(202);
  expect(
    (
      await request.post(`${API}/v1/qa/reports`, { data: { project_id: projectId, suite: 'x', results: [] } })
    ).status(),
  ).toBe(401);

  await qaNav.getByRole('link', { name: 'Automated Tests' }).click();
  await expect(page.getByRole('heading', { level: 1, name: 'Automated tests' })).toBeVisible();
  const suites = page.getByTestId('suite-row');
  await expect(suites).toHaveCount(2);
  const unitRow = suites.filter({ has: page.getByRole('link', { name: 'unit', exact: true }) });
  await expect(unitRow).toContainText('Passed');
  await expect(unitRow.getByTestId('suite-pass-rate')).toHaveText('100%');
  await expect(unitRow).toContainText('Success');
  const nightlyRow = suites.filter({ has: page.getByRole('link', { name: 'nightly-e2e' }) });
  await expect(nightlyRow).toContainText('Failed');
  await expect(nightlyRow.getByTestId('suite-pass-rate')).toHaveText('50%');
  await expect(page.getByTestId('report-row')).toHaveCount(2);
  await nightlyRow.getByRole('link', { name: 'nightly-e2e' }).click();
  await expect(page.getByTestId('report-pass-rate')).toHaveText('50%');
  await expect(page.getByRole('list', { name: 'Test results' })).toContainText(XSS_MESSAGE);
  await expect(page.locator('img[src="x"]')).toHaveCount(0);

  // Release candidate for the fix commit: gates over the plan, the automated suites and defects.
  await qaNav.getByRole('link', { name: 'Release Readiness' }).click();
  await page.getByRole('button', { name: 'New release candidate' }).click();
  const rcForm = page.getByRole('region', { name: 'New release candidate' });
  await rcForm.getByLabel('Name', { exact: true }).fill('Storefront 1.4');
  await rcForm.getByLabel('Version label').fill('v1.4.0');
  await expect(rcForm.getByLabel('Environment')).toHaveValue('staging');
  await rcForm.getByLabel('Repository 1').fill(REPO);
  await rcForm.getByLabel('Commit SHA 1').fill(FIX_SHA);
  await expect(rcForm.getByTestId('gate-editor')).toHaveCount(6);
  await rcForm.getByRole('button', { name: 'Remove gate GitHub checks' }).click();
  await rcForm.getByRole('button', { name: 'Remove gate Code review' }).click();
  await expect(rcForm.getByTestId('gate-editor')).toHaveCount(4);
  await rcForm.getByLabel('Manual test plans: Plan ids (one per line)').fill(planId);
  await rcForm.getByRole('button', { name: 'Create release candidate' }).click();
  await expect(page).toHaveURL(/\/qa\/readiness\/[^/?]+\?project=/);
  await expect(page.getByRole('heading', { level: 2, name: /Storefront 1\.4/ })).toBeVisible();
  await expect(page.getByText('Not assessed yet.', { exact: false })).toBeVisible();

  await page.getByRole('button', { name: 'Run assessment' }).click();
  const assessment = page.getByTestId('assessment');
  await expect(assessment).toContainText('Ready for approval');
  const gates = assessment.getByTestId('gate-result');
  await expect(gates).toHaveCount(4);
  const gate = (label: string) => gates.filter({ hasText: label });
  await expect(gate('Manual test plans')).toHaveAttribute('data-result', 'passed');
  await expect(gate('Manual test plans')).toContainText('Plan Checkout regression: all 1 case(s) passed');
  await expect(gate('Automated test suites')).toHaveAttribute('data-result', 'passed');
  await expect(gate('Automated test suites')).toContainText('Suite unit passed');
  await expect(gate('Automated test suites')).not.toContainText('nightly-e2e');
  await expect(gate('Defect threshold')).toHaveAttribute('data-result', 'passed');
  await expect(gate('Owner approval')).toHaveAttribute('data-result', 'incomplete');

  // Owner approval records a decision only.
  await page.getByLabel('Decision notes').fill('All gates green on the fix commit');
  await page.getByRole('button', { name: 'Approve release' }).click();
  await expect(page.getByTestId('approval')).toContainText('Approved');
  await expect(page.getByTestId('approval')).toContainText('All gates green on the fix commit');

  // Nothing submitted above ever executed as script.
  expect(await page.evaluate(() => (globalThis as { __qaXss?: number }).__qaXss)).toBeUndefined();
});
