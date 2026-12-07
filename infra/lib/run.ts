/** Loads the capacity configuration, synthesizes every scenario and evaluates it (shared by the CLI and the tests). */
import { execFileSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import * as os from 'node:os';
import * as path from 'node:path';
import type { BaselineFile, LimitsFile, ScenarioEvaluation, Thresholds } from './capacity';
import { evaluateScenario } from './capacity';
import type { Meta } from './report';
import { SCENARIOS, buildMarkdown, buildReadiness, buildReport } from './report';
import { synthBackend } from './synth';

export const CAPACITY_DIR = path.join('infra', 'capacity');
export const REPORT_JSON = path.join(CAPACITY_DIR, 'report.json');
export const REPORT_MD = path.join(CAPACITY_DIR, 'report.md');
export const READINESS_JSON = path.join('backend', 'readiness', 'infra_capacity.json');

export interface CapacityConfig {
  limits: LimitsFile;
  thresholds: Thresholds;
  baseline: BaselineFile;
}

const readJson = <T>(file: string): T => JSON.parse(readFileSync(file, 'utf8')) as T;

export function loadConfig(repoDir: string): CapacityConfig {
  const dir = path.join(repoDir, CAPACITY_DIR);
  const thresholds = readJson<Thresholds>(path.join(dir, 'thresholds.json'));
  if (!(thresholds.warn < thresholds.high && thresholds.high < thresholds.block && thresholds.block <= 100)) {
    throw new Error('thresholds.json: expected warn < high < block <= 100');
  }
  return {
    limits: readJson<LimitsFile>(path.join(dir, 'limits.json')),
    thresholds,
    baseline: readJson<BaselineFile>(path.join(dir, 'baseline.json')),
  };
}

export function synthAndEvaluate(repoDir: string, config: CapacityConfig): ScenarioEvaluation[] {
  const tmp = mkdtempSync(path.join(os.tmpdir(), 'pml-capacity-'));
  try {
    return SCENARIOS.map((s) => {
      const synth = synthBackend({ repoDir, outDir: path.join(tmp, s.name), env: s.env });
      return evaluateScenario(
        s.name,
        s.description,
        Object.values(synth.stacks),
        config.limits,
        config.thresholds,
        config.baseline,
      );
    });
  } finally {
    rmSync(tmp, { recursive: true, force: true });
  }
}

export function gitSha(repoDir: string): string | null {
  try {
    return execFileSync('git', ['rev-parse', 'HEAD'], { cwd: repoDir, encoding: 'utf8' }).trim();
  } catch {
    return null;
  }
}

/** The three report files, keyed by path relative to the repository. */
export function renderAll(meta: Meta, evals: ScenarioEvaluation[], config: CapacityConfig): Record<string, string> {
  const json = (v: unknown) => `${JSON.stringify(v, null, 2)}\n`;
  return {
    [REPORT_JSON]: json(buildReport(meta, evals, config.thresholds, config.baseline.release)),
    [REPORT_MD]: `${buildMarkdown(meta, evals, config.thresholds, config.baseline.release)}\n`,
    [READINESS_JSON]: json(buildReadiness(meta, evals, config.thresholds)),
  };
}

/** Files whose committed content differs from a fresh synthesis (compared with the committed generated_at/git_sha). */
export function staleFiles(repoDir: string, evals: ScenarioEvaluation[], config: CapacityConfig): string[] {
  let meta: Meta;
  try {
    const committed = readJson<Meta>(path.join(repoDir, REPORT_JSON));
    meta = { generated_at: committed.generated_at, git_sha: committed.git_sha };
  } catch {
    return [REPORT_JSON, REPORT_MD, READINESS_JSON];
  }
  const fresh = renderAll(meta, evals, config);
  return Object.entries(fresh)
    .filter(([file, content]) => {
      try {
        return readFileSync(path.join(repoDir, file), 'utf8') !== content;
      } catch {
        return true;
      }
    })
    .map(([file]) => file);
}
