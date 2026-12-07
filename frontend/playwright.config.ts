import { defineConfig, devices } from '@playwright/test';

// End-to-end tests run the React app in mock-auth mode against scripts/local_api.py,
// which executes the real Lambda handlers on an in-memory AWS emulation (moto).
// They do NOT touch real AWS. Live AWS verification is a separate, manual step.
const python = process.env.PYTHON ?? 'python3';

export default defineConfig({
  testDir: './e2e',
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [['list'], ['html', { open: 'never' }]] : 'list',
  timeout: 60_000,
  use: {
    baseURL: 'http://localhost:5173',
    trace: 'off',
    ...(process.env.PW_CHROMIUM_PATH
      ? { launchOptions: { executablePath: process.env.PW_CHROMIUM_PATH } }
      : {}),
  },
  projects: [
    { name: 'desktop', use: { ...devices['Desktop Chrome'] }, testIgnore: /responsive\.spec\.ts/ },
    { name: 'mobile', use: { ...devices['Pixel 7'] }, testMatch: /responsive\.spec\.ts/ },
  ],
  webServer: [
    {
      command: `${python} ../scripts/local_api.py --port 8787 --ai`,
      url: 'http://127.0.0.1:8787/v1/agents',
      reuseExistingServer: !process.env.CI,
      timeout: 60_000,
      ignoreHTTPSErrors: true,
    },
    {
      command: 'npx vite --mode e2e --port 5173 --strictPort',
      url: 'http://localhost:5173',
      reuseExistingServer: !process.env.CI,
      timeout: 60_000,
    },
  ],
});
