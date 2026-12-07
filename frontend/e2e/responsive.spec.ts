import { expect, test } from '@playwright/test';
import { registerAndSignIn, uniqueEmail } from './helpers';

test('navigation works on mobile', async ({ page }) => {
  await registerAndSignIn(page, uniqueEmail('mobile'));
  const toggle = page.getByRole('button', { name: 'Toggle navigation' });
  await expect(toggle).toBeVisible();
  await toggle.click();
  await page.getByRole('link', { name: 'API Keys', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'API Keys' })).toBeVisible();
  await expect(toggle).toHaveAttribute('aria-expanded', 'false');
});

test('public pages render on mobile', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByRole('heading', { name: /Agent Monitoring/ })).toBeVisible();
  await page.goto('/docs');
  await expect(page.getByRole('heading', { name: 'Documentation' })).toBeVisible();
});

test('v0.2 modules are reachable and usable on mobile', async ({ page }) => {
  await registerAndSignIn(page, uniqueEmail('mobile-v02'));
  const toggle = page.getByRole('button', { name: 'Toggle navigation' });
  for (const name of ['Projects', 'GitHub', 'Activity', 'Settings']) {
    await toggle.click();
    await page
      .getByRole('navigation', { name: 'Dashboard' })
      .getByRole('link', { name, exact: true })
      .click();
    await expect(page.getByRole('heading', { level: 1, name })).toBeVisible();
    // No horizontal page overflow at phone width.
    const overflow = await page.evaluate<number>('document.documentElement.scrollWidth - window.innerWidth');
    expect(overflow).toBeLessThanOrEqual(1);
  }
});
