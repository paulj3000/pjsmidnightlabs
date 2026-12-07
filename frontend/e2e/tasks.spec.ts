import { expect, test, type Page } from '@playwright/test';
import { createProject, dashboardApi, registerAndSignIn, uniqueEmail } from './helpers';

// v0.4 Task Manager end to end, through the real UI against scripts/local_api.py (no route mocking):
// tasks with acceptance criteria on the Kanban board, the verification gate, dependencies and the
// graph, requirements coverage, milestone progress, corrective tasks from QA defects, tenant isolation
// and rendering of user content as text.

// User-supplied text that must render as text, never as markup.
const SCRIPT_TITLE = 'Checkout <script>window.__taskXss = 1</script> totals';
const IMG_TEXT = '<img src=x onerror="window.__taskXss = 2"> broken image';

const xssFired = (page: Page) => page.evaluate(() => (globalThis as { __taskXss?: number }).__taskXss);

/** Creates a task through the New task form and returns its id (the browser lands on the task page). */
async function createTaskInUi(
  page: Page,
  projectId: string,
  fields: {
    title: string;
    criteria?: string[];
    description?: string;
    milestone?: string;
    requirementId?: string;
  },
) {
  await page.goto(`/tasks/new?project=${projectId}`);
  const form = page.getByRole('form', { name: 'Task' });
  await form.getByLabel('Title').fill(fields.title);
  if (fields.description) await form.getByLabel('Description').fill(fields.description);
  if (fields.criteria) await form.getByLabel('Acceptance criteria').fill(fields.criteria.join('\n'));
  if (fields.milestone) {
    const milestone = form.getByLabel('Milestone');
    await expect(milestone.locator('option', { hasText: fields.milestone })).toHaveCount(1);
    await milestone.selectOption({ label: fields.milestone });
  }
  if (fields.requirementId) {
    await form.getByText('Linked requirements, defects and tests').click();
    await form.getByLabel('Requirement ids').fill(fields.requirementId);
  }
  await form.getByRole('button', { name: 'Create task' }).click();
  await expect(page).toHaveURL(/\/tasks\/tsk_[^/?]+\?project=/);
  await expect(page.getByTestId('task-title')).toHaveText(fields.title);
  return new URL(page.url()).pathname.split('/').pop()!;
}

/** Moves a card with its "Move to" menu and waits for the board to show it in the new column. */
async function moveOnBoard(page: Page, key: string, label: string, column: string) {
  await page.getByLabel(`Move ${key} to`, { exact: true }).selectOption({ label });
  await expect(page.getByTestId('board-announcer')).toContainText(`Moved ${key} to ${label}.`);
  await expect(
    page.getByTestId(`column-${column}`).getByTestId('board-card').filter({ hasText: key }),
  ).toHaveCount(1);
}

test('tasks on the board: create with criteria, move through the workflow, verification needs evidence', async ({
  page,
}) => {
  await registerAndSignIn(page, uniqueEmail('tasks'));
  const projectId = await createProject(page, 'Storefront');

  // Two tasks with acceptance criteria. The <script> in the title and the <img> in the description
  // are stored and shown as text.
  const taskId = await createTaskInUi(page, projectId, {
    title: SCRIPT_TITLE,
    description: IMG_TEXT,
    criteria: ['Totals include tax', 'Discount codes apply once'],
  });
  await expect(page.getByRole('region', { name: 'Task summary' })).toContainText('TASK-1');
  await expect(page.getByText(IMG_TEXT)).toBeVisible();
  await expect(page.getByTestId('criterion')).toHaveCount(2);
  await expect(page.getByRole('heading', { name: /Acceptance criteria/ })).toContainText('(0 of 2 met)');
  await createTaskInUi(page, projectId, { title: 'Payment retries', criteria: ['Retries three times'] });

  // The Kanban board shows both in Backlog.
  await page
    .getByRole('navigation', { name: 'Task sections' })
    .getByRole('link', { name: 'Board', exact: true })
    .click();
  await expect(page).toHaveURL(new RegExp(`/tasks/board\\?project=${projectId}`));
  const backlog = page.getByTestId('column-backlog');
  await expect(backlog.getByTestId('board-card')).toHaveCount(2);
  await expect(backlog).toContainText(SCRIPT_TITLE);
  await expect(backlog).toContainText('Payment retries');

  // Move TASK-1 through the workflow with the keyboard-accessible "Move to" menu.
  await moveOnBoard(page, 'TASK-1', 'Ready for development', 'ready_for_development');
  await moveOnBoard(page, 'TASK-1', 'In development', 'in_development');
  await moveOnBoard(page, 'TASK-1', 'Ready for QA', 'ready_for_qa');
  await moveOnBoard(page, 'TASK-1', 'QA in progress', 'qa_in_progress');
  await expect(backlog.getByTestId('board-card')).toHaveCount(1);

  // Verified is refused by the server while criteria are unmet; the reason is shown to the user.
  await page.getByLabel('Move TASK-1 to', { exact: true }).selectOption({ label: 'Verified' });
  await expect(page.getByTestId('board-announcer')).toContainText(
    'TASK-1 was not moved. Every acceptance criterion must be met with evidence first.',
  );
  await expect(page.getByTestId('board-announcer')).toContainText('2 acceptance criterion/criteria not met');
  await expect(
    page.getByTestId('column-qa_in_progress').getByTestId('board-card').filter({ hasText: 'TASK-1' }),
  ).toHaveCount(1);
  await expect(page.getByTestId('column-verified').getByTestId('board-card')).toHaveCount(0);

  // On the task page, Verified is listed as unavailable with the same reason.
  await page.getByTestId('board-card').filter({ hasText: 'TASK-1' }).getByRole('link').click();
  await expect(page).toHaveURL(new RegExp(`/tasks/${taskId}\\?project=`));
  const statusPanel = page.getByRole('region', { name: 'Change status' });
  const newStatus = statusPanel.getByLabel('New status');
  await expect(newStatus.locator('option[value="verified"]')).toHaveText('Verified (unavailable)');
  await expect(newStatus.locator('option[value="verified"]')).toBeDisabled();
  await statusPanel.getByText('Why some statuses are unavailable').click();
  await expect(statusPanel).toContainText('must be met with evidence before verification');

  // History records every move.
  const history = page.getByRole('region', { name: 'History' });
  await expect(history).toContainText('Changed status from Ready for QA to QA in progress');
  await expect(history).toContainText('Changed status from Backlog to Ready for development');

  // A criterion cannot be marked met without evidence.
  const criteria = page.getByRole('region', { name: /Acceptance criteria/ });
  await criteria.getByRole('button', { name: 'Edit criterion: Totals include tax' }).click();
  let editor = criteria.getByRole('form', { name: 'Edit criterion' });
  await editor.getByLabel('Met').check();
  await expect(editor.getByText('Add evidence before marking this criterion met.')).toBeVisible();
  await expect(editor.getByRole('button', { name: 'Save criterion' })).toBeDisabled();
  await editor.getByLabel('Evidence (required)').selectOption('note');
  await editor.getByLabel('Evidence note (required)').fill('Checked on staging with three carts');
  await editor.getByRole('button', { name: 'Save criterion' }).click();
  await expect(criteria.getByRole('heading')).toContainText('(1 of 2 met)');
  await expect(criteria.getByTestId('criterion-evidence')).toContainText(
    'Evidence: Note · Checked on staging with three carts',
  );

  // One criterion still unmet: still not verifiable.
  await expect(newStatus.locator('option[value="verified"]')).toBeDisabled();

  await criteria.getByRole('button', { name: 'Edit criterion: Discount codes apply once' }).click();
  editor = criteria.getByRole('form', { name: 'Edit criterion' });
  await editor.getByLabel('Met').check();
  await editor.getByLabel('Evidence (required)').selectOption('qa_run');
  await editor.getByLabel('Evidence id').fill('run_regression_42');
  await editor.getByRole('button', { name: 'Save criterion' }).click();
  await expect(criteria.getByRole('heading')).toContainText('(2 of 2 met)');

  // Now Verified is allowed.
  await expect(newStatus.locator('option[value="verified"]')).toHaveText('Verified');
  await newStatus.selectOption('verified');
  await statusPanel.getByRole('button', { name: 'Change status' }).click();
  await expect(statusPanel.getByRole('status')).toHaveText('Status changed to Verified.');
  await expect(page.getByRole('region', { name: 'Task summary' })).toContainText('Verified');
  await expect(history).toContainText('Changed status from QA in progress to Verified');

  // The board agrees.
  await page.goto(`/tasks/board?project=${projectId}`);
  await expect(page.getByTestId('column-verified').getByTestId('board-card')).toContainText(SCRIPT_TITLE);

  await expect(page.locator('script', { hasText: '__taskXss' })).toHaveCount(0);
  await expect(page.locator('img[src="x"]')).toHaveCount(0);
  expect(await xssFired(page)).toBeUndefined();
});

test('dependencies: a prerequisite gates its dependent, and the graph shows it', async ({
  page,
  request,
}) => {
  const email = uniqueEmail('deps');
  await registerAndSignIn(page, email);
  const projectId = await createProject(page, 'Platform API');
  const api = dashboardApi(request, email);
  const design = await api.post(`/v1/projects/${projectId}/tasks`, { title: 'Design API schema' });
  const build = await api.post(`/v1/projects/${projectId}/tasks`, { title: 'Implement API endpoints' });
  await api.post(`/v1/projects/${projectId}/tasks/${build.task_id}/transition`, {
    to: 'ready_for_development',
  });

  // Add the prerequisite from the dependent's page.
  await page.goto(`/tasks/${build.task_id}?project=${projectId}`);
  const deps = page.getByRole('region', { name: 'Dependencies' });
  await expect(deps).toContainText('No prerequisites.');
  await deps.getByLabel('Dependency type').selectOption('prerequisite');
  await deps.getByLabel('Find task').fill('Design');
  await deps.getByRole('button', { name: 'Find' }).click();
  await deps.getByRole('button', { name: `Add ${design.key} as dependency` }).click();
  await expect(deps.getByRole('status')).toHaveText(`Added prerequisite ${design.key}.`);
  const dep = deps.getByTestId('dependency');
  await expect(dep).toHaveCount(1);
  await expect(dep).toContainText('Design API schema');
  await expect(dep).toContainText('Not satisfied');
  await expect(deps.getByTestId('blocked-by')).toHaveText(
    `Waiting on ${design.key} before development can start.`,
  );

  // Starting development is refused while the prerequisite is open.
  const newStatus = page.getByRole('region', { name: 'Change status' }).getByLabel('New status');
  await expect(newStatus.locator('option[value="in_development"]')).toHaveText(
    'In development (unavailable)',
  );
  await expect(newStatus.locator('option[value="in_development"]')).toBeDisabled();
  await page.getByText('Why some statuses are unavailable').click();
  await expect(page.getByRole('region', { name: 'Change status' })).toContainText(
    `Prerequisite tasks are not complete: ${design.key}.`,
  );

  // The prerequisite lists its dependent.
  await dep.getByRole('link', { name: 'Design API schema' }).click();
  await expect(page.getByTestId('task-title')).toHaveText('Design API schema');
  await expect(page.getByRole('region', { name: 'Dependencies' })).toContainText('Implement API endpoints');

  // Board: the dependent shows its open prerequisite.
  await page.goto(`/tasks/board?project=${projectId}`);
  await expect(page.getByTestId('board-card').filter({ hasText: 'Implement API endpoints' })).toContainText(
    'Waiting on 1 prerequisite',
  );

  // Dependency graph page.
  await page
    .getByRole('navigation', { name: 'Task sections' })
    .getByRole('link', { name: 'Dependencies', exact: true })
    .click();
  await expect(page.getByRole('heading', { level: 1, name: 'Dependencies' })).toBeVisible();
  await expect(page.getByTestId('graph-summary')).toContainText('1 dependencies');
  await expect(page.getByTestId('graph-summary')).toContainText('1 not yet satisfied');
  const edge = page.getByTestId('graph-edge');
  await expect(edge).toHaveCount(1);
  await expect(edge).toContainText(/Implement API endpoints.*requires.*Design API schema.*Not satisfied/);
  await expect(page.getByRole('list', { name: 'Dependency tree' })).toContainText('Implement API endpoints');
});

test('requirements and milestones: coverage through linked tasks and milestone progress', async ({
  page,
}) => {
  await registerAndSignIn(page, uniqueEmail('reqs'));
  const projectId = await createProject(page, 'Mobile app');

  // Requirement with an acceptance criterion; markup in the title stays text.
  const reqTitle = 'Users can reset <b>passwords</b> <img src=x onerror="window.__taskXss = 3">';
  await page.goto(`/requirements/new?project=${projectId}`);
  const reqForm = page.getByRole('form', { name: 'Requirement' });
  await reqForm.getByLabel('Title').fill(reqTitle);
  await reqForm.getByRole('button', { name: 'Add acceptance criterion' }).click();
  await reqForm
    .getByLabel('Acceptance criterion 1', { exact: true })
    .fill('A reset link is emailed within a minute');
  await reqForm.getByRole('button', { name: 'Create requirement' }).click();
  await expect(page).toHaveURL(/\/requirements\/req_[^/?]+\?project=/);
  const requirementId = new URL(page.url()).pathname.split('/').pop()!;
  await expect(page.getByRole('heading', { level: 2, name: reqTitle })).toBeVisible();
  await expect(page.getByRole('region', { name: 'Linked tasks' })).toContainText(
    'No tasks reference this requirement',
  );

  // Not covered yet in the traceability matrix.
  await page
    .getByRole('navigation', { name: 'Requirements sections' })
    .getByRole('link', { name: 'Traceability', exact: true })
    .click();
  let row = page.getByTestId('trace-row').filter({ hasText: 'Users can reset' });
  await expect(row).toHaveCount(1);
  await expect(row.locator('td').nth(1)).toHaveText('None');

  // Milestone.
  await page.goto(`/tasks/milestones?project=${projectId}`);
  await page.getByRole('button', { name: 'New milestone' }).click();
  await page.getByLabel('Name').fill('Beta release');
  await page.getByRole('button', { name: 'Create milestone' }).click();
  await expect(page).toHaveURL(/\/tasks\/milestones\/[^/?]+\?project=/);
  await expect(page.getByRole('heading', { level: 2, name: 'Beta release' })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Tasks (0)' })).toBeVisible();

  // A task in the milestone that implements the requirement.
  const taskId = await createTaskInUi(page, projectId, {
    title: 'Password reset email',
    criteria: ['Email contains a single-use link'],
    milestone: 'MS-1 · Beta release',
    requirementId,
  });
  const linked = page.getByRole('region', { name: 'Linked work' });
  await expect(linked).toContainText('REQ-1');
  await expect(linked.getByRole('link', { name: reqTitle })).toBeVisible();
  await expect(page.getByRole('region', { name: 'Details' })).toContainText('MS-1 · Beta release');

  // Requirement coverage: the task is listed on the requirement and in the matrix.
  await linked.getByRole('link', { name: reqTitle }).click();
  await expect(page).toHaveURL(new RegExp(`/requirements/${requirementId}`));
  await expect(page.getByRole('list', { name: 'Linked tasks' })).toContainText('Password reset email');
  await page
    .getByRole('navigation', { name: 'Requirements sections' })
    .getByRole('link', { name: 'Traceability', exact: true })
    .click();
  row = page.getByTestId('trace-row').filter({ hasText: 'Users can reset' });
  await expect(row.locator('td').nth(1)).toHaveText('1 (0 verified)');

  // Milestone progress counts the task.
  await page.goto(`/tasks/milestones?project=${projectId}`);
  const msRow = page.getByTestId('milestone-row').filter({ hasText: 'Beta release' });
  await expect(msRow).toContainText('1 tasks');
  await msRow.getByRole('link', { name: 'Beta release' }).click();
  await expect(page.getByRole('heading', { name: 'Tasks (1)' })).toBeVisible();
  await expect(page.getByTestId('milestone-task')).toContainText('Password reset email');
  const progress = page.getByRole('region', { name: 'Progress' }).getByTestId('milestone-progress');
  await expect(progress.locator('dt', { hasText: 'Total tasks' }).locator('+ dd')).toHaveText('1');
  await expect(progress.locator('dt', { hasText: 'Outstanding' }).first().locator('+ dd')).toHaveText('1');
  await expect(progress.getByTestId('percent').first()).toContainText('Development progress');

  // Moving the task forward is reflected in the milestone's progress.
  await page.getByTestId('milestone-task').getByRole('link', { name: 'Password reset email' }).click();
  await expect(page).toHaveURL(new RegExp(`/tasks/${taskId}`));
  const statusPanel = page.getByRole('region', { name: 'Change status' });
  await statusPanel.getByLabel('New status').selectOption('ready_for_development');
  await statusPanel.getByRole('button', { name: 'Change status' }).click();
  await expect(statusPanel.getByRole('status')).toHaveText('Status changed to Ready for development.');
  await statusPanel.getByLabel('New status').selectOption('in_development');
  await statusPanel.getByRole('button', { name: 'Change status' }).click();
  await expect(statusPanel.getByRole('status')).toHaveText('Status changed to In development.');
  await page
    .getByRole('region', { name: 'Details' })
    .getByRole('link', { name: 'MS-1 · Beta release' })
    .click();
  await expect(
    page.getByTestId('milestone-progress').locator('dt', { hasText: 'In development' }).locator('+ dd'),
  ).toHaveText('1');

  expect(await xssFired(page)).toBeUndefined();
  await expect(page.locator('img[src="x"]')).toHaveCount(0);
});

test('a QA defect becomes one corrective task', async ({ page, request }) => {
  const email = uniqueEmail('corrective');
  await registerAndSignIn(page, email);
  const projectId = await createProject(page, 'Checkout');
  const api = dashboardApi(request, email);
  const defectTitle = `Totals wrong ${IMG_TEXT}`;
  const defect = await api.post(`/v1/qa/projects/${projectId}/defects`, {
    title: defectTitle,
    severity: 'high',
    reproduction_steps: '1. Add two items\n2. Apply <script>window.__taskXss = 4</script>',
    expected_behavior: 'Total is discounted',
    actual_behavior: 'Total is the full price',
  });

  await page.goto(`/qa/defects/${defect.defect_id}?project=${projectId}`);
  const card = page.getByRole('region', { name: 'Corrective task' });
  await card.getByRole('button', { name: 'Create corrective task' }).click();
  await expect(card).toContainText('Created corrective task TASK-1.');
  await card.getByRole('link', { name: 'TASK-1' }).click();

  await expect(page).toHaveURL(/\/tasks\/tsk_[^/?]+\?project=/);
  await expect(page.getByTestId('task-title')).toContainText(defectTitle);
  await expect(
    page.getByRole('region', { name: 'Linked work' }).getByRole('link', { name: defect.defect_id }),
  ).toBeVisible();
  await expect(page.getByTestId('criterion').first()).toBeVisible();
  await expect(page.getByRole('region', { name: /Acceptance criteria/ })).toContainText('Not met');

  // Back on the defect: the link to the task replaces the create button (one task per defect).
  await page.goto(`/qa/defects/${defect.defect_id}?project=${projectId}`);
  await expect(card.getByRole('link', { name: 'Open the corrective task' })).toBeVisible();
  await expect(card.getByRole('button', { name: 'Create corrective task' })).toHaveCount(0);

  // The API also deduplicates.
  const again = await api.post(
    `/v1/qa/projects/${projectId}/defects/${defect.defect_id}/corrective-task`,
    {},
  );
  expect(again.created).toBe(false);
  expect(again.task.key).toBe('TASK-1');

  await expect(page.locator('img[src="x"]')).toHaveCount(0);
  expect(await xssFired(page)).toBeUndefined();
});

test('tasks are isolated between accounts', async ({ browser, request }) => {
  const aliceEmail = uniqueEmail('alice-tasks');
  const alice = await (await browser.newContext()).newPage();
  await registerAndSignIn(alice, aliceEmail);
  const projectId = await createProject(alice, 'Alice secret project');
  const task = await dashboardApi(request, aliceEmail).post(`/v1/projects/${projectId}/tasks`, {
    title: 'Alice-Secret-Task',
  });

  const bobEmail = uniqueEmail('bob-tasks');
  const bob = await (await browser.newContext()).newPage();
  await registerAndSignIn(bob, bobEmail);
  await bob.goto('/tasks');
  await expect(bob.getByText('No projects yet')).toBeVisible();
  await bob.goto(`/tasks/${task.task_id}?project=${projectId}`);
  await expect(bob.getByText('No projects yet')).toBeVisible();
  await expect(bob.locator('body')).not.toContainText('Alice-Secret-Task');

  const bobApi = dashboardApi(request, bobEmail);
  expect((await bobApi.get(`/v1/projects/${projectId}/tasks/${task.task_id}`)).status).toBe(404);
  expect((await bobApi.get(`/v1/projects/${projectId}/tasks`)).status).toBe(404);
  const bobTasks = await bobApi.get('/v1/tasks');
  expect(JSON.stringify(bobTasks.body)).not.toContain('Alice-Secret-Task');
});
