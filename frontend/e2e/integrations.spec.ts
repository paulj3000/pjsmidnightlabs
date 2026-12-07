import { expect, test } from '@playwright/test';
import { createProject, registerAndSignIn, uniqueEmail } from './helpers';

// v0.4 integrations end to end against scripts/local_api.py with its SIMULATED Trello (an in-process
// fake of the Trello API; nothing is sent to trello.com). The credentials below are the simulated
// ones printed by the local API at start-up (SIMULATED_TRELLO in scripts/local_api.py).
const SIMULATED_TRELLO = {
  api_key: 'simulated-trello-api-key-local-only',
  token: 'simulated-trello-token-local-only',
};
const BOARD = 'Simulated Product Board';
const CARDS = [
  'Login page (simulated card)',
  'Crash on save (simulated card)',
  'Update onboarding copy (simulated card)',
];

test('connect simulated Trello, bind a board, sync, and see imported tasks; writes are off by default', async ({
  page,
}) => {
  await registerAndSignIn(page, uniqueEmail('trello'));
  const projectId = await createProject(page, 'Product');

  // Connect through the UI.
  await page
    .getByRole('navigation', { name: 'Dashboard' })
    .getByRole('link', { name: 'Integrations' })
    .click();
  await expect(page.getByText('No connections yet')).toBeVisible();
  await page.getByRole('link', { name: 'Connect Trello', exact: true }).click();
  await expect(page).toHaveURL(/\/integrations\/trello\/new$/);
  await page.getByLabel('Connection name').fill('Product Trello');
  await page.getByLabel('Trello API key').fill(SIMULATED_TRELLO.api_key);
  await page.getByLabel('Trello token').fill(SIMULATED_TRELLO.token);
  await page.getByRole('button', { name: 'Connect Trello' }).click();
  await expect(page).toHaveURL(/\/integrations\/[^/]+$/);
  const connectionUrl = page.url();

  // Connected, read-only: the write switch is off and every write action is disabled.
  const summary = page.getByRole('region', { name: 'Product Trello' });
  await expect(summary).toContainText('Active');
  await expect(summary).toContainText('Read-only');
  await expect(summary).toContainText('simulated-user');
  const writes = page.getByRole('region', { name: 'Synchronization and write access' });
  await expect(writes.getByLabel('Allow Midnight Labs to write to Trello')).not.toBeChecked();
  for (const action of [
    'Create cards',
    'Update linked cards',
    'Move cards between allowed lists',
    'Add comments',
  ]) {
    const box = writes.getByLabel(action);
    await expect(box).toBeDisabled();
    await expect(box).not.toBeChecked();
  }
  await expect(writes.getByRole('button', { name: 'Save' })).toBeDisabled();

  // Discover boards and bind one to the project; binding runs the initial read-only import.
  const boards = page.getByRole('region', { name: 'Boards', exact: true });
  await boards.getByRole('button', { name: 'Discover boards' }).click();
  const boardRow = boards.getByTestId('board-row').filter({ hasText: BOARD });
  await expect(boardRow).toHaveCount(1);
  await boardRow.getByLabel(`Project for ${BOARD}`).selectOption(projectId);
  await boardRow.getByRole('button', { name: `Bind ${BOARD}` }).click();
  await expect(boards).toContainText(`Bound “${BOARD}”.`);
  await expect(boardRow).toContainText('Bound to Product');
  const binding = page.getByRole('region', { name: 'Bound boards' }).getByTestId('binding-row');
  await expect(binding).toHaveCount(1);
  await expect(binding).toContainText(BOARD);
  await expect(binding).toContainText('Product');

  // Manual sync.
  await binding.getByRole('button', { name: `Sync ${BOARD} now` }).click();
  await expect(page.getByRole('region', { name: 'Bound boards' })).toContainText(
    `Synchronization of “${BOARD}” was queued.`,
  );
  const runs = page.getByRole('region', { name: 'Synchronization history' });
  await runs.getByRole('button', { name: 'Refresh' }).click();
  await expect(runs.getByTestId('sync-run-row')).toHaveCount(2);
  await expect(runs.getByTestId('sync-run-row').last()).toContainText('3 created');

  // Imported cards are tasks of the project.
  await page.goto(`/tasks/list?project=${projectId}`);
  const rows = page.getByTestId('task-row');
  for (const card of CARDS) await expect(rows.filter({ hasText: card })).toHaveCount(1);
  await expect(rows).toHaveCount(CARDS.length);

  // An imported task is marked as coming from Trello.
  await rows.filter({ hasText: CARDS[0] }).getByRole('link', { name: CARDS[0] }).click();
  await expect(page.getByTestId('task-title')).toHaveText(CARDS[0]);
  const refs = page.getByRole('region', { name: 'External references' });
  await expect(refs).toContainText('Trello');
  const created = page.getByRole('region', { name: 'History' }).getByTestId('history-entry').filter({
    hasText: 'Created the task',
  });
  await expect(created).toContainText('integration:trello');
  await expect(created).toContainText('Sync');

  // The connection list shows it read-only too.
  await page.goto('/integrations');
  const card = page.getByTestId('connection-card');
  await expect(card).toHaveCount(1);
  await expect(card).toContainText('Product Trello');
  await expect(card).toContainText('Read-only');
  await card.getByRole('link', { name: 'Product Trello' }).click();
  await expect(page).toHaveURL(connectionUrl);
});
