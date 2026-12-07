// Read-only rendered smoke test of the public website (no sign-in, no form submission).
//
//   node scripts/verify_deployment.mjs [baseUrl] [screenshotDir]
//
// Defaults: https://pjsmidnightlabs.com and ./deploy-screenshots. Requires the `playwright` package
// (installed at the repo root for the e2e suite) and a Chromium build (`npx playwright install chromium`).
// Honours HTTPS_PROXY. Exits non-zero if a page fails to render its expected heading or logs a page error.
import { mkdirSync } from 'node:fs';
import { join } from 'node:path';
import { chromium } from 'playwright';

const base = (process.argv[2] || 'https://pjsmidnightlabs.com').replace(/\/$/, '');
const outDir = process.argv[3] || 'deploy-screenshots';
mkdirSync(outDir, { recursive: true });

// Public pages only. `expect` is a case-insensitive text that must be visible once the SPA has rendered.
const pages = [
  { name: 'home', path: '/', expect: /midnight labs/i },
  { name: 'docs', path: '/docs', expect: /documentation|docs/i },
  {
    name: 'docs-orchestrator',
    path: '/docs/orchestrator',
    expect: /remote orchestration/i,
  },
  { name: 'docs-tasks', path: '/docs/tasks', expect: /task/i },
  { name: 'docs-trello', path: '/docs/integrations/trello', expect: /trello/i },
];
const viewports = [
  { name: 'desktop', viewport: { width: 1440, height: 900 }, isMobile: false },
  { name: 'mobile', viewport: { width: 390, height: 844 }, isMobile: true },
];

const proxy = process.env.HTTPS_PROXY || process.env.https_proxy;
const browser = await chromium.launch(proxy ? { proxy: { server: proxy } } : {});
let failures = 0;
try {
  for (const vp of viewports) {
    const context = await browser.newContext({
      viewport: vp.viewport,
      isMobile: vp.isMobile,
      hasTouch: vp.isMobile,
      deviceScaleFactor: 1,
    });
    for (const p of pages) {
      const page = await context.newPage();
      const errors = [];
      const failedRequests = [];
      page.on('pageerror', (e) => errors.push(String(e)));
      page.on('console', (m) => m.type() === 'error' && errors.push(`console: ${m.text()}`));
      page.on('requestfailed', (r) => failedRequests.push(`${r.url()} ${r.failure()?.errorText}`));
      const started = Date.now();
      const resp = await page.goto(base + p.path, {
        waitUntil: 'networkidle',
        timeout: 45_000,
      });
      const chain = [];
      for (let r = resp?.request(); r; r = r.redirectedFrom()) chain.unshift(r.url());
      let visible = false;
      try {
        await page.getByText(p.expect).first().waitFor({ state: 'visible', timeout: 15_000 });
        visible = true;
      } catch {
        visible = false;
      }
      const shot = join(outDir, `${p.name}-${vp.name}.png`);
      await page.screenshot({ path: shot, fullPage: false });
      const overflow = await page.evaluate(
        () => document.documentElement.scrollWidth > window.innerWidth + 1,
      );
      const ok = visible && errors.length === 0;
      if (!ok) failures += 1;
      console.log(
        JSON.stringify({
          page: p.name,
          viewport: vp.name,
          status: resp?.status(),
          finalUrl: page.url(),
          redirectChain: chain,
          title: await page.title(),
          expectedTextVisible: visible,
          horizontalOverflow: overflow,
          pageErrors: errors,
          failedRequests,
          ms: Date.now() - started,
          screenshot: shot,
        }),
      );
      await page.close();
    }
    await context.close();
  }
} finally {
  await browser.close();
}
process.exit(failures ? 1 : 0);
