// Playwright: write JUnit XML, then send it:
//   npx playwright test
//   examples/qa/send-junit.sh reports/playwright-junit.xml e2e playwright
// (large reports are uploaded automatically by send-junit.sh and by the Python SDK)
import { defineConfig } from '@playwright/test';

export default defineConfig({
  reporter: [['list'], ['junit', { outputFile: 'reports/playwright-junit.xml' }]],
});
