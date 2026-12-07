/**
 * Template diff guard (owner brief sections 11 and 18). Synthesizes amplify/backend.ts at a base ref (checked out with
 * `git worktree add --detach` into a temporary directory, sharing this checkout's node_modules) and in this working
 * tree, for every scenario, then lists every create / update / replace-risk / delete per stack.
 * Exits 1 when a stateful resource would be deleted, change type, or change a replacement-triggering property
 * (unless infra/diff-allowlist.json lists it, which needs an owner decision). No AWS calls.
 *
 * Usage: npm run infra:diff -- --base origin/main [--out infra/capacity/diff.md] [--tmp DIR]
 */
import { execFileSync } from 'node:child_process';
import {
  existsSync,
  mkdirSync,
  mkdtempSync,
  readFileSync,
  realpathSync,
  rmSync,
  symlinkSync,
  writeFileSync,
} from 'node:fs';
import * as os from 'node:os';
import * as path from 'node:path';
import { fileURLToPath } from 'node:url';
import type { AllowlistEntry, StackDiff } from '../infra/lib/diff';
import { diffStack, guardFailures, renderDiffMarkdown } from '../infra/lib/diff';
import { SCENARIOS } from '../infra/lib/report';
import { synthBackend } from '../infra/lib/synth';

const repoDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const arg = (name: string): string | undefined => {
  const i = process.argv.indexOf(name);
  return i >= 0 ? process.argv[i + 1] : undefined;
};
const baseRef = arg('--base') ?? 'origin/main';
const outFile = arg('--out');
const tmpRoot = arg('--tmp') ?? process.env.INFRA_DIFF_TMP ?? os.tmpdir();

const git = (...args: string[]): string => execFileSync('git', args, { cwd: repoDir, encoding: 'utf8' }).trim();
const baseSha = git('rev-parse', '--verify', `${baseRef}^{commit}`);
const headSha = git('rev-parse', 'HEAD');
const dirty = git('status', '--porcelain', '--', 'amplify', 'backend', 'package.json') !== '';
const allowlist: AllowlistEntry[] = JSON.parse(
  readFileSync(path.join(repoDir, 'infra', 'diff-allowlist.json'), 'utf8'),
).entries;

mkdirSync(tmpRoot, { recursive: true });
const tmp = mkdtempSync(path.join(tmpRoot, 'pml-infra-diff-'));
const baseDir = path.join(tmp, 'base');
const sections: string[] = [];
let failed = 0;
try {
  git('worktree', 'add', '--detach', baseDir, baseSha);
  symlinkSync(realpathSync(path.join(repoDir, 'node_modules')), path.join(baseDir, 'node_modules'), 'dir');
  for (const scenario of SCENARIOS) {
    const base = existsSync(path.join(baseDir, 'amplify', 'backend.ts'))
      ? synthBackend({ repoDir: baseDir, outDir: path.join(tmp, `out-base-${scenario.name}`), env: scenario.env })
          .stacks
      : {};
    const head = synthBackend({
      repoDir,
      outDir: path.join(tmp, `out-head-${scenario.name}`),
      env: scenario.env,
    }).stacks;
    const names = [...new Set([...Object.keys(base), ...Object.keys(head)])].sort((a, b) =>
      a === 'root' ? -1 : b === 'root' ? 1 : a.localeCompare(b),
    );
    const diffs: StackDiff[] = names.map((n) => diffStack(n, base[n]?.template, head[n]?.template, allowlist));
    const fails = guardFailures(diffs);
    failed += fails.length;
    sections.push(renderDiffMarkdown('Template diff', diffs, scenario.name));
    console.log(`scenario ${scenario.name}: ${fails.length ? `FAIL (${fails.length})` : 'PASS'}`);
    for (const d of diffs) {
      const c = (k: string) => d.resources.filter((r) => r.kind === k).length;
      console.log(
        `  ${d.stack.padEnd(6)} ${d.status.padEnd(9)} create=${c('create')} update=${c('update')} replace-risk=${c('replace-risk')} delete=${c('delete')} sections=${d.sections.length}`,
      );
    }
    for (const f of fails) console.error(`  FAIL ${f.stack}/${f.logicalId} (${f.type}): ${f.failure}`);
  }
} finally {
  try {
    git('worktree', 'remove', '--force', baseDir);
  } catch {
    /* already gone */
  }
  rmSync(tmp, { recursive: true, force: true });
  try {
    git('worktree', 'prune');
  } catch {
    /* ignore */
  }
}

const header = [
  '# Infrastructure template diff',
  '',
  `Base \`${baseRef}\` (${baseSha.slice(0, 12)}) -> head ${headSha.slice(0, 12)}${dirty ? ' + uncommitted changes' : ''}. ` +
    'Synthesized from `amplify/backend.ts` with `npm run infra:diff`; no AWS calls. ' +
    'Stateful types, replacement-triggering properties and the failure rules are in `infra/lib/diff.ts`; ' +
    'allowlist: `infra/diff-allowlist.json`.',
  '',
  `**Result: ${failed ? 'FAIL' : 'PASS'}**`,
  '',
].join('\n');
const markdown = `${header}\n${sections.join('\n')}\n`;
if (outFile) writeFileSync(path.resolve(repoDir, outFile), markdown);
if (process.env.GITHUB_STEP_SUMMARY) writeFileSync(process.env.GITHUB_STEP_SUMMARY, markdown, { flag: 'a' });
console.log(failed ? `\nresult: FAIL (${failed} blocking change(s))` : '\nresult: PASS');
process.exit(failed ? 1 : 0);
