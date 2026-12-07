/**
 * Infrastructure capacity gate (owner brief section 12). Synthesizes amplify/backend.ts for every scenario in
 * infra/lib/report.ts, measures each CloudFormation template and API against infra/capacity/limits.json and the
 * thresholds/baseline exceptions, and
 *   --check (default): exits 1 on any gate failure (AWS limit exceeded, block threshold without baseline, growth
 *                      beyond baseline) or when the committed reports are stale;
 *   --write:           regenerates infra/capacity/report.{json,md} and backend/readiness/infra_capacity.json.
 * No AWS calls. Usage: npm run infra:capacity [-- --write]
 */
import { writeFileSync } from 'node:fs';
import * as path from 'node:path';
import { fileURLToPath } from 'node:url';
import { failuresOf } from '../infra/lib/capacity';
import { gitSha, loadConfig, renderAll, staleFiles, synthAndEvaluate } from '../infra/lib/run';

const repoDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const write = process.argv.includes('--write');
const config = loadConfig(repoDir);
const evals = synthAndEvaluate(repoDir, config);

for (const e of evals) {
  console.log(`\n== scenario ${e.name}`);
  for (const i of e.items) {
    if (i.scope === 'lambda' && i.status === 'ok' && !i.failures.length) continue;
    if (i.metric.startsWith('max_') || i.metric === 'access_log_format_bytes' || i.metric === 'stages') continue;
    const who = `${i.stack}${i.subject ? `/${i.subject}` : ''}`;
    console.log(
      `  ${who.padEnd(34)} ${i.metric.padEnd(24)} ${String(i.value).padStart(7)} / ${String(i.limit).padEnd(7)} ${String(i.percent).padStart(5)}%  ${i.status}`,
    );
  }
}
const failures = failuresOf(evals);
let code = 0;
if (failures.length) {
  console.error('\nCapacity gate FAILED:');
  for (const f of failures) console.error(`  - ${f}`);
  code = 1;
}
if (write) {
  const files = renderAll({ generated_at: new Date().toISOString(), git_sha: gitSha(repoDir) }, evals, config);
  for (const [file, content] of Object.entries(files)) writeFileSync(path.join(repoDir, file), content);
  console.log(`\nWrote ${Object.keys(files).join(', ')}`);
} else {
  const stale = staleFiles(repoDir, evals, config);
  if (stale.length) {
    console.error(
      `\nCommitted capacity reports are stale: ${stale.join(', ')}. Run: npm run infra:capacity -- --write`,
    );
    code = 1;
  }
}
console.log(code ? '\nresult: FAIL' : '\nresult: PASS');
process.exit(code);
