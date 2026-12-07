/**
 * Synthesizes the REAL Amplify backend (amplify/backend.ts) the way `ampx pipeline-deploy` does, without AWS calls:
 * the backend file runs under tsx with the Amplify CDK context keys and CDK_OUTDIR set, and the App auto-synthesizes
 * into a cloud assembly. The nested stack templates are exactly what CloudFormation receives (including the
 * cross-stack parameters/outputs CDK generates between auth, pml and ai), which an in-process test harness cannot show.
 */
import { execFileSync } from 'node:child_process';
import { existsSync, mkdirSync, readFileSync, readdirSync, rmSync } from 'node:fs';
import * as path from 'node:path';

export type CfnTemplate = {
  Resources?: Record<
    string,
    { Type: string; Properties?: Record<string, unknown>; DependsOn?: unknown; [k: string]: unknown }
  >;
  Outputs?: Record<string, unknown>;
  Parameters?: Record<string, unknown>;
  Mappings?: Record<string, unknown>;
  [k: string]: unknown;
};

export interface SynthesizedStack {
  /** Nested stack name as given to backend.createStack / Amplify (auth, pml, ai, ...); "root" for the parent. */
  name: string;
  /** Logical id of the AWS::CloudFormation::Stack resource in the root template ("" for root). */
  logicalId: string;
  template: CfnTemplate;
  /** Size of the synthesized template file in bytes (what is uploaded to S3 for CloudFormation). */
  bytes: number;
}

export interface SynthResult {
  stacks: Record<string, SynthesizedStack>;
  outDir: string;
}

/** Production-like Amplify identity used for synthesis (no account id: the backend never needs one). */
export const SYNTH_CONTEXT = {
  'amplify-backend-namespace': 'd1963zeeaondu0',
  'amplify-backend-name': 'main',
  'amplify-backend-type': 'branch',
};

/** Build-environment variables the backend reads; cleared before each synthesis so the caller's shell can't leak in. */
const BACKEND_ENV = /^(PML_|AWS_BRANCH$|AWS_APP_ID$|CDK_)/;

export function synthBackend(opts: { repoDir: string; outDir: string; env: Record<string, string> }): SynthResult {
  const { repoDir, outDir } = opts;
  rmSync(outDir, { recursive: true, force: true });
  mkdirSync(outDir, { recursive: true });
  const env: Record<string, string> = {};
  for (const [k, v] of Object.entries(process.env)) if (v !== undefined && !BACKEND_ENV.test(k)) env[k] = v;
  Object.assign(env, opts.env, { CDK_OUTDIR: outDir, CDK_CONTEXT_JSON: JSON.stringify(SYNTH_CONTEXT) });
  const tsx = path.join(repoDir, 'node_modules', '.bin', 'tsx');
  if (!existsSync(tsx)) throw new Error(`tsx not found at ${tsx} (run npm install)`);
  execFileSync(tsx, [path.join('amplify', 'backend.ts')], { cwd: repoDir, env, stdio: ['ignore', 'pipe', 'pipe'] });
  return readAssembly(outDir);
}

/** Reads a cloud assembly: the root template and every nested stack template it references. */
export function readAssembly(outDir: string): SynthResult {
  const files = readdirSync(outDir);
  const rootFile = files.find((f) => f.endsWith('.template.json') && !f.endsWith('.nested.template.json'));
  const assetsFile = files.find((f) => f.endsWith('.assets.json'));
  if (!rootFile || !assetsFile) throw new Error(`no root template/assets manifest in ${outDir}`);
  const load = (f: string): SynthesizedStack['template'] => JSON.parse(readFileSync(path.join(outDir, f), 'utf8'));
  const size = (f: string): number => readFileSync(path.join(outDir, f)).length;
  const assets = JSON.parse(readFileSync(path.join(outDir, assetsFile), 'utf8')) as {
    files: Record<string, { source: { path: string } }>;
  };
  const root = load(rootFile);
  const stacks: Record<string, SynthesizedStack> = {
    root: { name: 'root', logicalId: '', template: root, bytes: size(rootFile) },
  };
  for (const [logicalId, res] of Object.entries(root.Resources ?? {})) {
    if (res.Type !== 'AWS::CloudFormation::Stack') continue;
    const url = JSON.stringify(res.Properties?.TemplateURL ?? '');
    const hash = /([0-9a-f]{64})\.json/.exec(url)?.[1];
    const file = hash ? assets.files[hash]?.source.path : undefined;
    if (!file) throw new Error(`cannot locate the template of nested stack ${logicalId}`);
    const name = logicalId.replace(/[0-9A-F]{8}$/, '');
    stacks[name] = { name, logicalId, template: load(file), bytes: size(file) };
  }
  return { stacks, outDir };
}
